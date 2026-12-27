package com.sanctionswatch.app.data.local

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.TypeConverters

@Database(entities = [ArticleEntity::class], version = 1, exportSchema = true)
@TypeConverters(ArticleConverters::class)
abstract class SanctionsDatabase : RoomDatabase() {
    abstract fun articles(): ArticleDao

    companion object {
        fun create(context: Context): SanctionsDatabase =
            Room.databaseBuilder(context.applicationContext, SanctionsDatabase::class.java, "sanctions.db")
                .build()
    }
}
